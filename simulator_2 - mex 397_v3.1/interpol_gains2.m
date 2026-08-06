function [out]= interpol_gains2(ygains)
% global  ColNo trng qrng factor
 ColNo = 3;
 factor=1;
    if iscell(ygains)
        ygains=cell2mat(ygains);
    end
    nVar = size(ygains,2)/ColNo;
    ygains=factor*ygains/1.;
    
    m = [ 0.5, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 15.0 ];
    h = [ 0.0, 5000.0, 10000.0, 15000.0, 20000.0, 25000.0, 30000.0, 35000.0, 40000.0,45000.0, 50000.0 ] ;
    
    m_m=[ 0.5, 5., 10., 15. ];
    h_h = [ 0., 10000., 30000., 50000. ];
    
%     m_m=[ 0.5, 3., 6., 10., 15. ];
%     h_h = [ 0., 10000., 20000., 30000., 50000. ];
    
        m_m = linspace(m(1),m(end),nVar/sqrt(nVar));
    h_h = linspace(h(1),h(end),nVar./sqrt(nVar));
    
    y = reshape(ygains,[nVar,ColNo]);%ygains;
%     y = y.*ygains(1:ColNo);
    for i=1:ColNo 
        yy = reshape(y(:,i),[length(h_h),length(m_m)]);
        gh =pchip(h_h',yy',h');
        gm =pchip(m_m,gh',m);
        gm_h(:,i) = reshape(gm,[],1);
        gm_h2(:,:,i)=gm;
    end

    gains = reshape(gm_h,[],1);

      out =gm_h';%gains';
      

    d=1;
    
end